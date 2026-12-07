# Coach Quality dashboard metrics

Source: completed coaching reviews from `GET /coach_api/coaching-recordings/quality/effectiveness`.
The backend omits unrated criteria and learner/evidence payloads. The frontend keeps
one worst rating per coach, meeting, form, and criterion before counting it.
Meeting identity is coach email plus the backend meeting key. Dates and month
boundaries use the LMS business time zone. A date range includes both end dates.

- **Meetings reviewed:** distinct coach and meeting keys in the selected period.
- **Red / Amber ratings:** assessed criteria with that rating in those meetings.
  Their denominator, when a rate is shown, is all assessed criteria.
- **Recurring issues:** distinct coach, form, and criterion combinations that
  received Red or Amber again at a later rated meeting. The earlier meeting may
  precede the selected period. The existing detailed report counts later flagged
  meetings separately; its repeat rate divides that count by all reviewed
  meetings for that coach in the selected period.
- **Ratings by month:** each month has a card with separate bars for Red, Amber,
  Green and Gold. Every bar uses the same 0–100% scale: its count divided by all
  assessed criteria in that month. Counts and percentages are always visible;
  Each rating also shows its plain-language meaning (Gold is high quality).
  A month with zero assessments has no percentage bars.
- **Red, Amber and Green by month:** one stacked bar per business-time-zone month
  adds the rated-criterion counts from all selected meetings in that month.
  This chart shows counts, while Ratings by month shows percentages.
- **Next review outcomes:** compares a previously Red or Amber criterion with its
  next rated meeting for the same coach, form, and criterion. Red to Amber is
  Improved; Amber to Red is Worsened; Red/Amber to Green/Gold is Resolved;
  staying Red/Amber is Repeated. The denominator is all eligible comparisons.
- **Improved / Declined %:** per month, `(Resolved + Improved) / compared criteria`
  and `Worsened / compared criteria`. Each month has a pie showing Improved,
  Declined and Unchanged as shares of all compared criteria. Slice sizes use
  counts; counts and percentages remain visible beside the pie and in tooltips.
  The legend explains the rating transitions. Unchanged criteria kept the same
  Red or Amber rating. A criterion with no
  eligible next rating is absent from both rates.
- **Coach table trend:** the same two rates over all meetings in the selected
  period, displayed separately with their numerators and compared-criteria
  denominator. No composite performance score is calculated.

Coach, form, and criterion filters narrow the review history before comparison.
Month and date-range filters select displayed meetings while retaining earlier
eligible ratings as history. PDF export uses the same selected reviews and
continues to show Red and Amber breakdowns by form and criterion.
Red and Amber KPI cards open colour-specific details without changing the other
dashboard metrics, charts, coach rows, recurring issues, or ticket list. The
header PDF export includes both colours; the details window can export its
single colour with the same coach, form, criterion, and period filters.
