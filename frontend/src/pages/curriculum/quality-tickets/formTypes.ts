/** Keep the Executive form groups and the ticket dashboard's form filter in sync. */
export function qualityFormTypeLabel(formName: string, formId = '') {
  const value = `${formName} ${formId}`.toLowerCase();
  if (value.includes('monthly coaching') || value.includes('mcm')) return 'Monthly Coaching';
  if (/progress review|\bpr\b/i.test(value)) return 'Progress Review';
  if (value.includes('gateway')) return 'Gateway Review';
  if (value.includes('epa')) return 'EPA Review';
  return formName;
}
