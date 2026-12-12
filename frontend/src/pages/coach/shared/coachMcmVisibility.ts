import type { CoachCalendarEvent } from './calendarEvents';

// Display-only exception for one confirmed duplicate legacy booking.
// Other calendar-only MCM bookings must remain visible to their coaches.
const duplicateBooking = {
  learnerId: '677',
  eventKey: 'review:677:REV-20260915110046361849EDCDC2D1F4F9:1',
};

export function isSuppressedCoachMcmBooking(event: CoachCalendarEvent): boolean {
  return event.source === 'mcr'
    && event.bookingOnly === true
    && String(event.learnerId || '') === duplicateBooking.learnerId
    && event.eventKey === duplicateBooking.eventKey;
}
