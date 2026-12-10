import type { ModuleHolidayCalendar } from '@/lib/curriculumApi';

/** Canonical empty calendar for drawer tests that exercise scheduling/saving. */
export function emptyModuleCalendar(moduleCatalogueId = ''): ModuleHolidayCalendar {
  return {
    moduleCatalogueId, cohortId: '', holidays: [], effectiveHolidays: [],
    decisions: [], editableHolidayIds: [],
    effectivePolicy: { country: 'GB', weekendDays: ['Saturday', 'Sunday'],
      observePublicHolidays: true, manualHolidays: [], excludedHolidayIds: [] },
  };
}
