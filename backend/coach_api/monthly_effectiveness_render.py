"""Small email chart and PDF for one coach; no learner or evidence details."""
from html import escape
from io import BytesIO

from PIL import Image as PILImage, ImageDraw, ImageFont
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


PURPLE = '#6b2ca0'
RED = '#dc3545'
INK = '#281d32'
MUTED = '#5f5966'


def _period(report):
    return f"{report['start']:%d %b %Y} to {report['cutoff']:%d %b %Y, %H:%M %Z}"


def _rate(part, total):
    return f'{part / total * 100:.1f}%' if total else '0.0%'


def chart_png(report):
    """Six UK calendar months; gaps mean there was no comparable rating."""
    image = PILImage.new('RGB', (900, 310), 'white')
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default()
    plot = (64, 22, 860, 238)
    for value in (0, 25, 50, 75, 100):
        y = plot[3] - round(value / 100 * (plot[3] - plot[1]))
        draw.line((plot[0], y, plot[2], y), fill='#e5e0e9', width=1)
        draw.text((9, y - 6), f'{value}%', fill=MUTED, font=font)
    points = report['trend']
    width = (plot[2] - plot[0]) / max(len(points) - 1, 1)
    for index, point in enumerate(points):
        x = round(plot[0] + index * width)
        draw.text((x - 22, 251), point['month'][5:] + '/' + point['month'][2:4], fill=INK, font=font)
    for field, colour in (('improvedPct', PURPLE), ('declinedPct', RED)):
        previous = None
        for index, point in enumerate(points):
            value = point[field]
            if value is None:
                previous = None
                continue
            current = (round(plot[0] + index * width), plot[3] - round(value / 100 * (plot[3] - plot[1])))
            if previous:
                draw.line((*previous, *current), fill=colour, width=4)
            draw.ellipse((current[0] - 5, current[1] - 5, current[0] + 5, current[1] + 5), fill=colour)
            previous = current
    draw.line((64, 289, 86, 289), fill=PURPLE, width=4)
    draw.text((91, 282), 'Improved %', fill=INK, font=font)
    draw.line((205, 289, 227, 289), fill=RED, width=4)
    draw.text((232, 282), 'Declined %', fill=INK, font=font)
    if not any(point['compared'] for point in points):
        draw.text((345, 120), 'No comparable ratings in this period', fill=MUTED, font=font)
    output = BytesIO()
    image.save(output, format='PNG')
    return output.getvalue()


def email_body(report):
    latest = report['trend'][-1]
    movement = (f"{latest['improved']} of {latest['compared']} improved ({latest['improvedPct']}%); "
                f"{latest['declined']} declined ({latest['declinedPct']}%).") if latest['compared'] else 'No comparable ratings this month.'
    period = _period(report)
    text = (f"Coach Effectiveness | {period}\n\n"
            f"Coach: {report['coachName']}\nMeetings reviewed: {report['meetings']}\n"
            f"Assessed criteria: {report['assessed']}\nRed: {report['red']} | Amber: {report['amber']} | "
            f"Green: {report['green']} | Gold: {report['gold']}\n"
            f"Recurring issues: {report['recurring']}\n"
            f"Improvement and decline: {movement}\n\n"
            'The chart covers the last six months. The attached PDF has the form and criterion breakdown.')
    html = ("<div style='font:14px Arial,sans-serif;color:#281d32;max-width:760px'>"
            f"<h2 style='color:{PURPLE}'>Coach Effectiveness</h2>"
            f"<p><strong>Coach:</strong> {escape(report['coachName'])}<br>"
            f"<strong>Period:</strong> {escape(period)}</p>"
            "<table role='presentation' style='border-collapse:collapse;width:100%'>"
            + ''.join(f"<tr><th style='text-align:left;padding:6px;border-bottom:1px solid #ddd'>{label}</th>"
                      f"<td style='padding:6px;border-bottom:1px solid #ddd'>{value}</td></tr>" for label, value in (
                          ('Meetings reviewed', report['meetings']), ('Assessed criteria', report['assessed']),
                          ('Red', report['red']), ('Amber', report['amber']), ('Green', report['green']),
                          ('Gold', report['gold']), ('Recurring issues', report['recurring'])))
            + f"</table><p><strong>Improvement and decline:</strong> {escape(movement)}</p>"
            "<p>Trend for the last six months:</p>"
            "<img src='cid:coach-effectiveness-trend' alt='Monthly improvement and decline chart' "
            "style='width:100%;max-width:700px;height:auto'>"
            "<p>The attached PDF has the form and criterion breakdown.</p></div>")
    return text, html


def report_pdf(report, chart):
    output = BytesIO()
    document = SimpleDocTemplate(output, pagesize=A4, leftMargin=15*mm, rightMargin=15*mm,
                                 topMargin=17*mm, bottomMargin=17*mm,
                                 title='Coach Effectiveness monthly report', author='Kent Business College')
    title = ParagraphStyle('title', fontName='Helvetica-Bold', fontSize=17, leading=21,
                           textColor=colors.HexColor(PURPLE), spaceAfter=10)
    normal = ParagraphStyle('normal', fontName='Helvetica', fontSize=9, leading=13,
                            textColor=colors.HexColor(INK), spaceAfter=7)
    section = ParagraphStyle('section', parent=normal, fontName='Helvetica-Bold', fontSize=11,
                             textColor=colors.HexColor(PURPLE), spaceBefore=11)
    story = [Paragraph('Coach Effectiveness', title),
             Paragraph(f"Coach: {escape(report['coachName'])}", normal),
             Paragraph(f"Period: {escape(_period(report))}", normal),
             Paragraph('Monthly quality summary', section)]
    summary = [['Meetings', 'Assessed', 'Red', 'Amber', 'Green', 'Gold', 'Recurring'],
               [str(report[key]) for key in ('meetings', 'assessed', 'red', 'amber', 'green', 'gold', 'recurring')]]
    story.append(_table(summary, [25*mm] * 7))
    latest = report['trend'][-1]
    story.append(Spacer(1, 8))
    story.append(Paragraph('Improvement and decline trend: last six months', section))
    if latest['compared']:
        story.append(Paragraph(f"Current month: {latest['improved']} of {latest['compared']} improved "
                               f"({_rate(latest['improved'], latest['compared'])}); "
                               f"{latest['declined']} declined ({_rate(latest['declined'], latest['compared'])}).", normal))
    else:
        story.append(Paragraph('No comparable ratings this month.', normal))
    story.append(Image(BytesIO(chart), width=175*mm, height=60*mm))
    story.append(Paragraph('A criterion is compared with its previous rating in the same form. '
                           'Red to Amber/Green/Gold and Amber to Green/Gold improve; Amber to Red declines. '
                           'Months without a comparison have no plotted value.', normal))
    story.append(Paragraph('Results by form', section))
    rows = [['Form', 'Meetings', 'Assessed', 'Red', 'Amber', 'Red rate', 'Amber rate']]
    for form in report['forms']:
        rows.append([Paragraph(escape(form['title']), normal), str(len(form['meetings'])),
                     str(form['assessed']), str(form['red']), str(form['amber']),
                     _rate(form['red'], form['assessed']), _rate(form['amber'], form['assessed'])])
    if len(rows) == 1:
        rows.append(['No completed quality reviews', '0', '0', '0', '0', '0.0%', '0.0%'])
    story.append(_table(rows, [65*mm, 19*mm, 22*mm, 14*mm, 17*mm, 19*mm, 19*mm]))
    for form in report['forms']:
        story.append(Paragraph('Criteria: ' + escape(form['title']), section))
        rows = [['Criterion', 'Assessed', 'Red', 'Amber', 'Red rate', 'Amber rate']]
        for item in sorted(form['criteria'].values(), key=lambda row: (-(row['red'] + row['amber']), row['label'])):
            rows.append([Paragraph(escape(item['label']), normal), str(item['assessed']),
                         str(item['red']), str(item['amber']), _rate(item['red'], item['assessed']),
                         _rate(item['amber'], item['assessed'])])
        story.append(_table(rows, [82*mm, 21*mm, 16*mm, 18*mm, 19*mm, 19*mm]))
    document.build(story)
    return output.getvalue()


def _table(rows, widths):
    table = Table(rows, colWidths=widths, repeatRows=1, hAlign='LEFT')
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#ebe4f2')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor(PURPLE)),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTNAME', (1, 1), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 8),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('LINEBELOW', (0, 0), (-1, -1), .4, colors.HexColor('#e4dce9')),
    ]))
    return table
