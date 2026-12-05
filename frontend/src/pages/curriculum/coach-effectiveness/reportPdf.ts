import { jsPDF } from 'jspdf';
import autoTable from 'jspdf-autotable';
import type { ratingsReport } from './model';

type Report = ReturnType<typeof ratingsReport>;
export type RatingReportSection = { rating: 'Red' | 'Amber'; report: Report };
type FilterLabels = { coach: string; form: string; criterion: string; month?: string; rating: string };
type ReportPdf = jsPDF & { lastAutoTable?: { finalY: number } };

const purple: [number, number, number] = [86, 40, 126];
const ink: [number, number, number] = [38, 28, 50];
const muted: [number, number, number] = [99, 91, 110];
const pale: [number, number, number] = [247, 244, 250];
const margin = 14;

const percent = (part: number, total: number) => `${total ? (part / total * 100).toFixed(1) : '0.0'}%`;
const pdfText = (value: string) => value.replace(/[\u2010-\u2015\u2212]/g, '-')
  .replace(/[\u2018\u2019]/g, "'").replace(/[\u201c\u201d]/g, '"')
  .replace(/\u2192/g, ' to ').replace(/\s+/g, ' ').trim();

function sectionTitle(doc: jsPDF, text: string, y: number) {
  doc.setFont('helvetica', 'bold');
  doc.setFontSize(10);
  doc.setTextColor(...ink);
  doc.text(pdfText(text), margin, y);
}

function tableOptions() {
  return {
    theme: 'grid' as const,
    margin: { left: margin, right: margin, top: 20, bottom: 19 },
    styles: { font: 'helvetica', fontSize: 8, cellPadding: 2.5, textColor: ink, overflow: 'linebreak' as const },
    headStyles: { fillColor: purple, textColor: [255, 255, 255] as [number, number, number], fontStyle: 'bold' as const },
    footStyles: { fillColor: pale, textColor: ink, fontStyle: 'bold' as const },
    alternateRowStyles: { fillColor: pale },
  };
}

export function buildCoachEffectivenessReportPdf(sections: RatingReportSection[], filters: FilterLabels) {
  if (!sections.length) throw new Error('Select at least one rating for the report.');
  const doc = new jsPDF({ unit: 'mm', format: 'a4' }) as ReportPdf;
  doc.setFillColor(...purple);
  doc.rect(0, 0, 210, 30, 'F');
  doc.setFont('helvetica', 'bold');
  doc.setFontSize(16);
  doc.setTextColor(255, 255, 255);
  doc.text('Meeting Quality Review Report', margin, 17);
  doc.setFontSize(8);
  doc.text('Coach Effectiveness', margin, 24);

  doc.setFont('helvetica', 'normal');
  doc.setFontSize(8);
  const coachLines = doc.splitTextToSize(`Coach: ${pdfText(filters.coach)}`, 85) as string[];
  const formLines = doc.splitTextToSize(`Form: ${pdfText(filters.form)}`, 81) as string[];
  const criterionLines = doc.splitTextToSize(`Criterion: ${pdfText(filters.criterion)}`, 85) as string[];
  const ratingLines = doc.splitTextToSize(`Rating: ${pdfText(filters.rating)}`, 81) as string[];
  const monthLines = doc.splitTextToSize(`Month: ${pdfText(filters.month ?? 'All months')}`, 174) as string[];
  const secondRowY = 43 + Math.max(coachLines.length, formLines.length) * 3.8 + 3;
  const thirdRowY = secondRowY + Math.max(criterionLines.length, ratingLines.length) * 3.8 + 3;
  const summaryY = thirdRowY + monthLines.length * 3.8 + 5;
  const sectionY = summaryY + 14;
  doc.setFillColor(...pale);
  doc.roundedRect(margin, 36, 182, summaryY - 30, 2, 2, 'F');
  doc.setTextColor(...muted);
  doc.text(coachLines, margin + 4, 43);
  doc.text(formLines, 109, 43);
  doc.text(criterionLines, margin + 4, secondRowY);
  doc.text(ratingLines, 109, secondRowY);
  doc.text(monthLines, margin + 4, thirdRowY);
  doc.setFont('helvetica', 'bold');
  doc.setTextColor(...ink);
  const first = sections[0].report;
  const summary = `${first.meetings} meetings  |  ${first.assessed} assessed criteria  |  ${sections.map(({ rating, report }) => `${report.flagged} ${rating}`).join('  |  ')}`;
  doc.text(summary, margin + 4, summaryY, { maxWidth: 174 });

  for (const [sectionIndex, { rating, report }] of sections.entries()) {
    const startY = sectionIndex ? 28 : sectionY;
    if (sectionIndex) doc.addPage();
    doc.setFont('helvetica', 'bold');
    doc.setFontSize(12);
    doc.setTextColor(...purple);
    doc.text(`${rating} ratings: ${report.flagged} of ${report.assessed} assessed (${percent(report.flagged, report.assessed)})`, margin, startY);
    sectionTitle(doc, '1. Number and types of meetings', startY + 8);
    autoTable(doc, {
      ...tableOptions(), startY: startY + 12,
      head: [['Form', 'Meetings', 'Assessed criteria', `${rating} ratings`, 'Overall rate']],
      body: report.forms.map((form) => [pdfText(form.title), String(form.meetings), String(form.assessed), String(form.flagged), percent(form.flagged, form.assessed)]),
      foot: [['Total', String(report.meetings), String(report.assessed), String(report.flagged), percent(report.flagged, report.assessed)]],
      columnStyles: { 0: { cellWidth: 78 } },
    });

    for (const [index, form] of report.forms.entries()) {
      let y = (doc.lastAutoTable?.finalY ?? startY + 12) + 12;
      const visibleCriteria = form.criteria.filter((criterion) => criterion.flagged > 0);
      const firstRowsHeight = (Math.min(visibleCriteria.length, 5) + 2) * 8;
      if (y > 272 - firstRowsHeight) { doc.addPage(); y = 28; }
      sectionTitle(doc, `${index + 2}. ${rating} ratings by criterion: ${form.title}`, y);
      autoTable(doc, {
        ...tableOptions(), startY: y + 4,
        head: [['Criterion', `${rating} / assessed`, 'Criterion rate', `Share of all ${rating}`]],
        body: visibleCriteria.map((criterion) => [
          pdfText(criterion.label), `${criterion.flagged} / ${criterion.assessed}`,
          percent(criterion.flagged, criterion.assessed), percent(criterion.flagged, report.flagged),
        ]),
        foot: [['Total', `${form.flagged} / ${form.assessed}`, percent(form.flagged, form.assessed), percent(form.flagged, report.flagged)]],
        columnStyles: { 0: { cellWidth: 78 } },
      });
    }
  }

  const pages = doc.getNumberOfPages();
  for (let page = 1; page <= pages; page += 1) {
    doc.setPage(page);
    if (page > 1) {
      doc.setFont('helvetica', 'bold');
      doc.setFontSize(8);
      doc.setTextColor(...purple);
      doc.text('Meeting Quality Review Report', margin, 12);
    }
    doc.setDrawColor(223, 216, 231);
    doc.line(margin, 283, 196, 283);
    doc.setFont('helvetica', 'normal');
    doc.setFontSize(7);
    doc.setTextColor(...muted);
    doc.text('Kent Business College', margin, 288);
    doc.text(`Page ${page} of ${pages}`, 196, 288, { align: 'right' });
  }
  return doc;
}

export function downloadCoachEffectivenessReportPdf(sections: RatingReportSection[], filters: FilterLabels) {
  buildCoachEffectivenessReportPdf(sections, filters).save('coach-effectiveness-report.pdf');
}
