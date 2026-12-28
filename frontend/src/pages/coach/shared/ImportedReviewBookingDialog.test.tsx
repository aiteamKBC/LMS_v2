import { StrictMode } from 'react';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { CoachCalendarEvent } from './calendarEvents';
import type { ReviewInstanceFormDefinition } from '@/api/reviewInstances';

const loadImportedReviewForBooking = vi.hoisted(() => vi.fn());
const fetchCoachReviewSlots = vi.hoisted(() => vi.fn());
const bookMigratedReview = vi.hoisted(() => vi.fn());
const rescheduleMigratedReview = vi.hoisted(() => vi.fn());
vi.mock('@/api/reviewInstances', async importOriginal => ({
  ...(await importOriginal<typeof import('@/api/reviewInstances')>()),
  fetchCoachReviewSlots, bookMigratedReview, rescheduleMigratedReview,
}));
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
  fetchCoachReviewSlots.mockReset();
  fetchCoachReviewSlots.mockResolvedValue([]);
  bookMigratedReview.mockReset();
  rescheduleMigratedReview.mockReset();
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

it('offers the first appointment for an in-progress Personal Support Plan when the server allows it', async () => {
  const event: CoachCalendarEvent = {
    id: 'imported-review:synthetic', eventKey: 'imported-review:synthetic', learnerId: 'learner-1',
    learner: 'Example Learner', source: 'progress-review', type: 'review', title: 'Personal Support Plan',
    status: 'in-progress', reviewSource: 'aptem', importedReviewType: 'Personal Support Plan',
  };
  const definition = {
    source: 'aptem', readOnly: true,
    instance: { id: event.id, learnerId: 42, status: 'in-progress', targetDate: '2027-01-15' },
    booking: { formRequired: false, status: 'in-progress', booked: false, conflict: false,
      canBook: true, canReschedule: false, eventKey: null, scheduledDate: null,
      scheduledTime: null, durationMinutes: null, meetingLink: null, syncState: null },
  } as ReviewInstanceFormDefinition;
  loadImportedReviewForBooking.mockResolvedValue(definition);
  fetchCoachReviewSlots.mockResolvedValue(['09:00']);
  bookMigratedReview.mockResolvedValue({ ...definition, booking: {
    ...definition.booking, booked: true, canBook: false, eventKey: event.id,
    scheduledDate: '2027-01-15', scheduledTime: '09:00', durationMinutes: 60,
    meetingLink: 'https://example.invalid/meeting', syncState: 'synced',
  } });
  const onSaved = vi.fn();

  render(<ImportedReviewBookingDialog event={event} viewingAsCoach={false}
    onClose={() => undefined} onSaved={onSaved} />);

  await waitFor(() => expect(fetchCoachReviewSlots).toHaveBeenCalled());
  expect(screen.getByText('Booking details')).toBeInTheDocument();
  expect(screen.queryByText(/Booking is not available in this review/)).not.toBeInTheDocument();
  const confirm = screen.getByRole('button', { name: 'Confirm booking' });
  await waitFor(() => expect(confirm).toBeEnabled());
  await userEvent.click(confirm);
  await waitFor(() => expect(bookMigratedReview).toHaveBeenCalledWith(event.id, expect.objectContaining({
    scheduledDate: '2027-01-15', scheduledTime: '09:00', durationMinutes: 60,
  })));
  expect(onSaved).toHaveBeenCalled();
});

it('moves an in-progress Personal Support Plan meeting without changing its plan status', async () => {
  const event: CoachCalendarEvent = {
    id: 'imported-review:synthetic', eventKey: 'imported-review:synthetic', learnerId: 'learner-1',
    learner: 'Example Learner', source: 'progress-review', type: 'review', title: 'Personal Support Plan',
    status: 'in-progress', reviewSource: 'aptem', importedReviewType: 'Personal Support Plan',
    calendarEventKey: 'imported-review:synthetic', scheduledDate: '2027-01-15', scheduledTime: '10:00',
    durationMinutes: 60, meetingLink: 'https://example.invalid/meeting',
  };
  const definition = {
    source: 'aptem', readOnly: true,
    instance: { id: event.id, learnerId: 42, status: 'in-progress', targetDate: '2027-01-15' },
    booking: { formRequired: false, status: 'in-progress', booked: true, conflict: false,
      canBook: false, canReschedule: true, eventKey: event.id, scheduledDate: '2027-01-15',
      scheduledTime: '10:00', durationMinutes: 60,
      meetingLink: 'https://example.invalid/meeting', syncState: 'synced' },
  } as ReviewInstanceFormDefinition;
  loadImportedReviewForBooking.mockResolvedValue(definition);
  fetchCoachReviewSlots.mockResolvedValue(['10:00', '11:00']);
  rescheduleMigratedReview.mockResolvedValue({ ...definition, booking: {
    ...definition.booking, scheduledTime: '11:00',
  } });
  const onSaved = vi.fn();

  render(<ImportedReviewBookingDialog event={event} viewingAsCoach={false}
    onClose={() => undefined} onSaved={onSaved} />);

  const save = await screen.findByRole('button', { name: 'Save new time' });
  await waitFor(() => expect(screen.getByRole('option', { name: '11:00' })).toBeInTheDocument());
  await userEvent.selectOptions(screen.getByLabelText('Time'), '11:00');
  await userEvent.click(save);
  await waitFor(() => expect(rescheduleMigratedReview).toHaveBeenCalledWith(event.id,
    expect.objectContaining({ scheduledDate: '2027-01-15', scheduledTime: '11:00', durationMinutes: 60 }),
    definition.booking));
  expect(bookMigratedReview).not.toHaveBeenCalled();
  expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ status: 'in-progress', scheduledTime: '11:00' }),
    'Review rescheduled.', expect.objectContaining({ definition: expect.any(Object) }));
});

it('books an in-progress imported Progress Review only when the server allows it', async () => {
  const event: CoachCalendarEvent = {
    id: 'imported-review:active-pr', eventKey: 'imported-review:active-pr', learnerId: 'learner-1',
    learner: 'Example Learner', source: 'progress-review', type: 'review', title: 'Progress Review',
    status: 'in-progress', reviewSource: 'aptem', importedReviewType: 'Progress Review',
  };
  const definition = {
    source: 'aptem', readOnly: false, migratedForm: true, localStatus: 'in-progress',
    instance: { id: event.id, learnerId: 42, status: 'in-progress', targetDate: '2027-01-15' },
    booking: { status: 'in-progress', booked: false, conflict: false,
      canBook: true, canReschedule: false, eventKey: null, scheduledDate: null,
      scheduledTime: null, durationMinutes: null, meetingLink: null, syncState: null },
  } as ReviewInstanceFormDefinition;
  loadImportedReviewForBooking.mockResolvedValue(definition);
  fetchCoachReviewSlots.mockResolvedValue(['09:00']);
  bookMigratedReview.mockResolvedValue({ ...definition, booking: {
    ...definition.booking, booked: true, canBook: false, eventKey: event.id,
    scheduledDate: '2027-01-15', scheduledTime: '09:00', durationMinutes: 60,
    meetingLink: 'https://example.invalid/meeting', syncState: 'synced',
  } });
  const onSaved = vi.fn();

  render(<ImportedReviewBookingDialog event={event} viewingAsCoach={false}
    onClose={() => undefined} onSaved={onSaved} />);

  const confirm = await screen.findByRole('button', { name: 'Confirm booking' });
  await waitFor(() => expect(confirm).toBeEnabled());
  await userEvent.click(confirm);
  await waitFor(() => expect(bookMigratedReview).toHaveBeenCalledTimes(1));
  expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ status: 'in-progress' }),
    'Review scheduled.', expect.objectContaining({ definition: expect.any(Object) }));
});

it('explains why an Outlook conflict still reserves LMS time', async () => {
  const event: CoachCalendarEvent = {
    id: 'imported-review:synthetic', eventKey: 'imported-review:synthetic', learnerId: 'learner-1',
    learner: 'Example Learner', source: 'progress-review', type: 'review', title: 'Progress Review',
    status: 'not-scheduled', reviewSource: 'aptem', importedReviewType: 'Progress Review',
  };
  loadImportedReviewForBooking.mockResolvedValue({
    source: 'aptem', readOnly: false, migratedForm: true,
    instance: { id: event.id, learnerId: 42, status: 'not-scheduled', targetDate: '2027-01-15' },
    booking: { status: 'not-scheduled', booked: false, conflict: false,
      canBook: true, canReschedule: false, eventKey: null, scheduledDate: null,
      scheduledTime: null, durationMinutes: null, meetingLink: null, syncState: null },
  } as ReviewInstanceFormDefinition);
  fetchCoachReviewSlots.mockImplementation(async (_learnerId, _date, _duration, options) => {
    options.onCalendarConflict?.(1);
    return ['15:00'];
  });

  render(<ImportedReviewBookingDialog event={event} viewingAsCoach={false}
    onClose={() => undefined} onSaved={() => undefined} />);

  expect(await screen.findByText(/Outlook Review booking differs from LMS or could not be verified/)).toBeInTheDocument();
  expect(screen.getByRole('option', { name: '15:00' })).toBeInTheDocument();
});
