import type { CurriculumHoliday, DeliveryCalendarPolicy, ModuleHolidayCalendar, ModuleHolidayDecisionPatch } from '@/lib/curriculumApi';

export const PRIVATE_CLOSURE_SAVE_MESSAGE = 'Private closures are preview-only. Saving them is currently unavailable. Your draft has been kept; remove it explicitly before saving.';

export function privateClosureSaveError(policy: DeliveryCalendarPolicy | null, sessionHolidays?: CurriculumHoliday[]) {
  return policy?.manualHolidays.length || sessionHolidays?.length ? PRIVATE_CLOSURE_SAVE_MESSAGE : '';
}

export function moduleDecisionSaveError(change: ModuleHolidayDecisionPatch | null, calendar: ModuleHolidayCalendar | null) {
  if (!change) return '';
  if (!calendar) return 'Load the Module holiday calendar before saving. Your selections have been kept.';
  const editable = new Set(calendar.editableHolidayIds);
  return change.holidayDecisionScope.some(id => !editable.has(id))
    ? 'Some edited holidays are no longer editable in this calendar. Restore their previous settings or undo those edits. Your draft has been kept.' : '';
}
