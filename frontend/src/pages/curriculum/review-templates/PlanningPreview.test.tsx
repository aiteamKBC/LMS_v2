import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { PreviewForm } from './TemplateEditor';
import type { TemplatePreview } from '@/api/migratedReviewTemplates';

afterEach(cleanup);

const preview = (title: string): TemplatePreview => ({ readOnly: false, sections: [{
  id: 'targets', title: 'Progress Targets & Actions', estimatedMinutes: 0,
  displayOrder: 1, enabled: true, fields: [{ id: 'agreed', title, fieldType: 'text_multiline',
    required: true, displayOrder: 1, configuration: {} }],
}] });

function chooseTargetMonth() {
  const date = within(screen.getByRole('group', { name: /Target month and year/ }));
  const month = date.getByRole('combobox', { name: 'Month' });
  const year = date.getByRole<HTMLSelectElement>('combobox', { name: 'Year' });
  expect(month).toHaveValue('');
  expect(year).toHaveValue('');
  const nextYear = year.options[1].value;
  expect(nextYear).toMatch(/^\d{4}$/);
  fireEvent.change(year, { target: { value: nextYear } });
  fireEvent.change(month, { target: { value: '03' } });
  expect(month).toHaveDisplayValue('March');
  expect(year).toHaveValue(nextYear);
}

it('shows month planning in the library previews for PR and PR + Skills Radar', () => {
  for (const family of ['PR', 'PR_SKILLS_RADAR'] as const) {
    const view = render(<PreviewForm family={family} preview={preview('Agreed progress targets & actions from this review.')} />);
    expect(screen.getByRole('button', { name: 'Add target' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Add target' }));
    chooseTargetMonth();
    view.unmount();
  }
});

it('shows a month picker in the imported MCM template preview', () => {
  const form: TemplatePreview = { readOnly: false, sections: [{
    ...preview('Agreed progress targets & actions from this review.').sections[0],
    fields: [
      { id: 'focus', title: 'Next Month Focus', fieldType: 'text_multiline', required: true,
        displayOrder: 1, configuration: {} },
      { id: 'evidence', title: 'Expected Evidence Next Month', fieldType: 'text_multiline', required: true,
        displayOrder: 2, configuration: {} },
    ],
  }] };
  render(<PreviewForm family="MCM" preview={form} />);
  fireEvent.click(screen.getByRole('button', { name: 'Add target' }));
  chooseTargetMonth();
  expect(screen.queryByLabelText(/Deadline date and time/)).not.toBeInTheDocument();
});
