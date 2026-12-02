/** Official IDs survive older API projections that omit the source field. */
export function isEnglandBankHoliday(holiday: { id?: string | number; source?: string; country?: string; division?: string }): boolean {
  return (!holiday.source || holiday.source === 'gov.uk')
    && (!holiday.country || holiday.country === 'GB')
    && (!holiday.division || holiday.division === 'england-and-wales')
    && (holiday.source === 'gov.uk' || String(holiday.id || '').startsWith('england-and-wales:'));
}
