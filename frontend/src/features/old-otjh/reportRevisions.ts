import type { MonthDetail } from './api';

/** Never put historical signatures on rows approved after their capture. */
export function exportReportRevisions(reports: MonthDetail[]): MonthDetail[] {
  return reports.flatMap(report => {
    if (report.report_revision !== 'current_after_approval') return [report];
    if (!report.signed_snapshots?.length) throw new Error('The original signed capture is unavailable. Refresh the report.');
    return [
      { ...report, student_signature: null, coach_signature: null },
      ...report.signed_snapshots,
    ];
  });
}
