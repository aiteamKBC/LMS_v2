import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it } from 'vitest';
import { PreviewForm } from './TemplateEditor';
import type { TemplatePreview } from '@/api/migratedReviewTemplates';

afterEach(cleanup);

const preview = (title: string): TemplatePreview => ({ readOnly: false, sections: [{
  id: 'targets', title: 'Progress Targets & Actions', estimatedMinutes: 0,
  displayOrder: 1, enabled: true, fields: [{ id: 'agreed', title, fieldType: 'text_multiline',
    required: true, displayOrder: 1, configuration: {} }],
}] });

it('shows deadline planning in the library previews for PR and PR + Skills Radar', () => {
  for (const family of ['PR', 'PR_SKILLS_RADAR'] as const) {
    const view = render(<PreviewForm family={family} preview={preview('Agreed progress targets & actions from this review.')} />);
    expect(screen.getByRole('button', { name: 'Add target' })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Add target' }));
    expect(screen.getByLabelText(/Deadline date and time/)).toBeVisible();
    view.unmount();
  }
});
