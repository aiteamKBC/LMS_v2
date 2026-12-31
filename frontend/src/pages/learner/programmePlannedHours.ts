export const programmePlannedHoursLabel = 'Planned OTJH';

const hoursFormatter = new Intl.NumberFormat('en-GB', { maximumFractionDigits: 2 });

export function formatProgrammePlannedHours(hours?: number | null): string {
  return hours == null ? '—' : `${hoursFormatter.format(hours)} h`;
}
