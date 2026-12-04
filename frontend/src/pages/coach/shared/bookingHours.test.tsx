import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { COACH_SESSION_MIN_TIME, coachSessionTimeError, coachSupportIntervalError } from './bookingHours';
import { ScheduleTimeInput } from './ScheduleControls';

afterEach(cleanup);

describe.each(['catch-up', 'student-support'])('%s booking hours', source => {
  it.each(['08:00', '08:30', '08:59'])('rejects %s', time => {
    expect(coachSessionTimeError(source, time)).toContain('09:00 UK time');
  });
  it.each(['09:00', '09:30', '18:00'])('accepts %s without adding an end-of-day rule', time => {
    expect(coachSessionTimeError(source, time)).toBeNull();
  });
});

it('leaves other workflows and the empty-field check to their own validation', () => {
  expect(coachSessionTimeError('review', '08:00')).toBeNull();
  expect(coachSessionTimeError('lms-introduction', '08:00')).toBeNull();
  expect(coachSessionTimeError('catch-up', '')).toBeNull();
});

it('explains Support quarter-hour starts without changing Catch-up or learner time validation', () => {
  expect(coachSupportIntervalError('student-support', '09:07')).toContain('15-minute intervals');
  expect(coachSupportIntervalError('student-support', '09:15')).toBeNull();
  expect(coachSupportIntervalError('catch-up', '09:07')).toBeNull();
  expect(coachSessionTimeError('student-support', '09:07')).toBeNull();
});

it('marks early time input invalid while keeping the entered value editable', () => {
  const onChange = vi.fn();
  const { rerender } = render(<label>Session time<ScheduleTimeInput value="08:30" onChange={onChange} min={COACH_SESSION_MIN_TIME} /></label>);
  const input = screen.getByLabelText('Session time');
  expect(input).toHaveValue('08:30');
  expect(input).toBeInvalid();
  fireEvent.change(input, { target: { value: '09:00' } });
  expect(onChange).toHaveBeenCalledWith('09:00');
  rerender(<label>Session time<ScheduleTimeInput value="09:00" onChange={onChange} min={COACH_SESSION_MIN_TIME} /></label>);
  expect(input).toBeValid();
});

it('preserves unconstrained ScheduleTimeInput consumers', () => {
  render(<label>Other time<ScheduleTimeInput value="08:00" onChange={vi.fn()} /></label>);
  expect(screen.getByLabelText('Other time')).toBeValid();
});
